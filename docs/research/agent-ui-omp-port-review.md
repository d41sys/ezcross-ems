# Review of agent-ui-omp-port.md

Status: review by architect subagent, 2026-10-08. Key claims hand-verified: hardcoded chat reply `conversation_service.py:189-217`, Fake adapter in lead run `agent_task.py:55`.

## Wrong or stale citations

- **Finding 5 and build step 1: Approve ignores card validity (plan-review-card.tsx:47,87-93; confirmed :45)**: Already fixed. `blocking` is computed at plan-review-card.tsx:46-47 and Approve has `disabled={blocking.length>0}` with an aria-describedby reason at :98-111. Story DrawerPlanPending (agent.stories.tsx:433-434) already covers it. :45 is `awaiting`; `confirmed` is :43. Fix: Delete finding 5 and step 1 (saves 0.5 d). At most, change tone='danger' to the doc's 'warning'.
- **§b: fold useAgentStream logic (ticket agent.ts:92, Last-Event-ID resume use-agent-stream.ts:59-63)**: There is nothing on the backend to fold. backend/app/api/v1/endpoints/agent.py has routes only at :47,60,77,96,115,147,170, with no `/stream-ticket` and no `/stream`. The hook also passes `headers` to the native EventSource (use-agent-stream.ts:63-65), which browsers ignore, so resume never worked. It also opens a relative URL that does not go through apiFetch (:58). Fix: Treat SSE as greenfield (backend step B3). Don't port the hook.
- **Finding 2 / decision g2: stream text deltas**: The chat turn calls no model. ConversationService.send_message builds assistant text from three hardcoded strings (conversation_service.py:190-215), and the endpoint passes no gateway_events (agent.py:126-132). The only model call is in the Celery lead run, which is hardwired to FakeAgentModelAdapter (agent_task.py:56 `# TODO: use configured provider`). Fix: Add an LLM-driven turn (step B2) before any token streaming.
- **agent-provider.tsx '12 useStates :52-60'**: 10 useState calls at :50-59 (isOpen…pending), plus the sendLock ref at :60. Fix: Edit text.
- **useSendAgentMessage :192-238**: Starts at agent-provider.tsx:202. Fix: Edit line ref.
- **AgentBlock agent-primitives.tsx:52**: :55 (AgentStatusGlyph :30, AGENT_MOTION :7 are correct). Fix: Edit line ref.
- **Seed setters agent.stories.tsx:75-98**: Seed is at :84; its docstring is at :83. Fix: Edit line ref.
- **omp client.ts:95-100 'rAF-coalesced commits', scheduleFrame :88-93**: scheduleFrame is :87-93, isCoalescable :97-101, and the actual deferred commit is :651-655. Fix: Cite :97-101 and :651-655.
- **agent-transcript.tsx:44-50 error → role=alert; reasoning row :52-60**: isError at :51, role={isError?'alert'} at :58, reasoning row starts at :62. Fix: Edit line refs.
- **approvePlan lib/api/agent.ts:76**: :76 is the doc comment; the function is :77 (§a cites :77 correctly). Fix: Use :77.
- **Step 9: 'MSW handlers for /messages + /stream'**: msw is not in frontend/package.json. Stories mock through `parameters.mockApi` (agent.stories.tsx:462-464). Fix: Reuse mockApi and extend it with an SSE body; don't add MSW.
- **§b restSseSource: map `tool_exec` → tool_execution_end**: The live worker path never emits tool_exec. agent_task.py:102-120 emits only `experiment_created`/`tool_error`. `tool_exec` is emitted only by orchestrator._emit_tool_exec (orchestrator.py:98-125), and orchestrator.execute_lead_run (:23) is dead code that only tests import (tests/services/agent/test_experiment_tool.py:40). Fix: Make agent_task call orchestrator.execute_lead_run; delete the duplicate loop.
- **Header: provider 'OpenAI Responses adapter'**: The adapter posts to `/chat/completions` (openai_responses.py:79-83), not the Responses API, and is non-streaming (`resp.json()` :85). Fix: State this in the doc. Streaming requires rewriting this adapter.

## Backend facts

- Gateway/adapter contract is batch: `async def stream(...) -> list[GatewayEvent]` (contracts.py:86, gateway.py:43, fake.py:24, openai_responses.py:46). Gateway retries (max_retries=2, gateway.py:40). Retrying after partial output would duplicate tokens.
- Events are run-scoped: AgentEvent.run_id is NOT NULL with UNIQUE(run_id, sequence) (models/agent.py:191-205). Sequence is allocated as max+1 inside the transaction (agent_repository.py:324-334), which races under concurrent writers. A chat turn has no run, so it cannot be stored there today.
- The only existing SSE pattern is DB polling in a StreamingResponse with heartbeats (experiments.py:906-958, :986-995). Auth is `get_current_user_sse` with the JWT in `?token=` (core/deps.py:33-35); there is no `id:` line and no resume.
- Redis is already the Celery broker and result backend (tasks/celery_app.py:5-8), and there is an async pool (core/cache.py:23-36).
- Run state machine already allows QUEUED→CANCELLED and RUNNING→CANCELLED (state.py:35,38). AgentRun.cancellation_requested_at exists (models/agent.py:171) but nothing reads it. AgentRun has no celery_task_id column. agent_task sets RUNNING without assert_run_transition (agent_task.py:51-52). It only marks COMPLETED if still RUNNING, which is cancel-safe.
- Experiment: ExperimentStatus has no CANCELLED (enums.py:143-147). The column is non-native `sa.Enum` (experiment.py:112-117); 'cancelled' (9 chars) fits the current length [INFERENCE: autogenerate may still emit a CHECK/length change]. Experiment.task_id exists (experiment.py:126). The runner has cooperative checkpoints only between stages/algorithms (experiment_runner.py:902, 1392 per algorithm, 1440). A single solver call is not interruptible [INFERENCE: Gurobi needs a callback or TimeLimit].

## Streaming design

1. Adapter contract: add `iter_events(request) -> AsyncIterator[GatewayEvent]` to AgentModelAdapter (contracts.py:82). Implement it in openai_responses.py with `client.stream('POST', ..., json={**body,'stream':True})` and parse `data:` chunks: choices[].delta.content → MessageDelta, tool_call fragments accumulated → ToolCallProposed at finish, `stream_options.include_usage` → Usage. Keep `stream()` as `[e async for e in iter_events()]` so callers stay unchanged, or migrate all three callers (clean cutover; preferred).
2. FakeAgentModelAdapter: yield its events with an optional per-chunk delay so stories and pytest exercise streaming (fake.py:24).
3. Gateway: retry only before the first emitted delta. After that, surface GatewayError → message_end stopReason 'error'.
4. New task `app.tasks.agent_task.run_chat_turn(turn_id)`. send_message persists the user message plus an `agent_turns` row (state queued, celery_task_id), enqueues, and returns 202 `{turn_id}`. The worker builds the prompt from context_service and InputCollector, consumes iter_events, XADDs frames to `agent:conv:{id}:events` (MAXLEN ~ 5000, TTL 24 h), and coalesces deltas to at most one frame per 50 ms. At the end it persists the final AgentMessage and appends durable frames (message_end, cards, plan, questions, agent_end) to agent_events.
5. Sequence: per-conversation monotonic `seq`, allocated with Redis INCR `agent:conv:{id}:seq` and also stored on durable agent_events rows. Requires migration: make run_id nullable, add turn_id FK, UNIQUE(conversation_id, sequence). Generate with `alembic revision --autogenerate`; never hand-edit.
6. SSE endpoint `GET /api/v1/agent/conversations/{id}/stream` in endpoints/agent.py. Ownership check via get_conversation(user_id, workspace_id) before streaming, as in experiments.py:980-984. Resume: honour the `Last-Event-ID` header (or `?after=`). Replay from Redis XRANGE when the stream still holds that seq, else from agent_events (durable frames only) followed by a `snapshot` frame. Then live XREAD BLOCK 15000. Emit `id: <seq>` on every frame and `: keep-alive` every 15 s. Headers as in experiments.py:989-994.
7. Auth: drop the ticket/EventSource design. The client uses `fetch` with a ReadableStream through a new `apiStream()` in lib/api/core (keeps the 'API only via lib/api' rule). The Authorization header and Last-Event-ID then work and the JWT stays out of the URL and access logs. If EventSource is kept anyway, add `POST /stream-ticket` with a single-use 60 s Redis ticket bound to (user, conversation) instead of reusing `?token=`.

Rejected:
- In-request StreamingResponse calling the model: abort and reconnect are tied to the HTTP connection, a uvicorn worker is held for the whole turn, and it diverges from the run path.
- DB polling for tokens (experiments.py pattern): about 20 writes/s per turn into Postgres plus 1 s latency. Acceptable only for durable frames.

## Abort turn

`POST /api/v1/agent/conversations/{id}/turns/{turn_id}/abort → 202 {turn: TurnResponse}`

- New TurnState enum: queued→running→completed|failed|aborted, plus assert_turn_transition in state.py with the same frozenset pattern as state.py:31-49.
- Service `TurnService.request_abort`: ownership check; if terminal, return the current state (idempotent, still 202). If queued: `celery_app.control.revoke(task_id)` without terminate, transition to ABORTED, emit agent_end. If running: set `cancellation_requested_at` and Redis key `agent:abort:{turn_id}` (EX 600).
- Worker checks the Redis flag between chunks (every chunk; it is a cheap GET, or a pub/sub listener sets an asyncio.Event) and before each tool call. On abort it closes the httpx stream (aclose), persists the partial text as an AgentMessage with stop_reason='aborted', and emits message_end{stopReason:'aborted'} then agent_end.
- Never use `revoke(terminate=True)`: it SIGTERMs mid-`asyncio.run` with an open DB transaction (agent_task.py:76). [INFERENCE: leaves an orphaned run/turn row]
- Rate limit: `@rate_limit('30/minute')` (pattern auth.py:34) on abort, cancel and send.

## Cancel run

`POST /api/v1/agent/conversations/{id}/runs/{run_id}/cancel → 202 {run: RunResponse}`

- Migration: add AgentRun.celery_task_id. Store `run_lead_agent.delay(...).id` (conversation_service.py:353) in it.
- QUEUED: revoke(task_id); assert_run_transition(QUEUED, CANCELLED); finished_at=now; emit `ems.run`.
- RUNNING: set cancellation_requested_at (already modelled, models/agent.py:171) and a Redis flag. The lead loop checks between gateway chunks and before each tool call. For child experiments created via create_and_enqueue (agent_task.py:94-99), propagate the cancel to the experiment.
- Experiment cancel needs ExperimentStatus.CANCELLED plus a runner check at the existing checkpoints (experiment_runner.py:902, 1392, 1440 and the forecasting/metalearn stage boundaries). It stops at the next algorithm boundary; the in-flight solve finishes. The UI must say 'Cancelling… stops after the current algorithm'. Optional: map Gurobi TimeLimit/callback interrupt [INFERENCE].
- Specialists: RUNNING/RETRYING→CANCELLED already allowed (state.py:60,64); cascade them.
- Idempotent: cancelling a terminal run returns it unchanged. A run whose state is COMPLETED races with cancel; the worker's `if run.status == RUNNING` guard (agent_task.py:124) wins safely.

## SSE frame schema v1

```
id: <seq>\nevent: <frame.t>\ndata: <json AgentFrame>\n\n
{
  "v": 1,
  "seq": "int, per conversation, strictly increasing",
  "conversation_id": "int",
  "turn_id": "int|null",
  "run_id": "int|null",
  "ts": "ISO-8601",
  "t": "'event' | 'ems' | 'snapshot' | 'error'"
}
```

**t_event (omp AgentEvent verbatim, wire/index.ts:181-195)**

- `{t:'event', event:{type:'agent_start'}}`
- `{type:'message_start', message:WireMessage}  // assistant id = 'msg_<db id>' once persisted, 'turn_<id>' while streaming`
- `{type:'message_update', message:WireMessage}  // FULL partial message like omp :187-188; server throttled to ≤20 Hz`
- `{type:'message_end', message:WireMessage & {stopReason:'stop'|'length'|'toolUse'|'error'|'aborted'}}`
- `{type:'tool_execution_start'|'tool_execution_update'|'tool_execution_end', toolCallId, toolName, args, partialResult?, result?, isError?}  // result = harness §7.1 envelope {outcome, details}`
- `{type:'notice', level, message, source?}`
- `{type:'agent_end'}`

**t_ems**

- `{t:'ems', kind:'cards', cards:InputCard[]}`
- `{t:'ems', kind:'plan', plan:AgentPlan|null}`
- `{t:'ems', kind:'questions', questions:string[]|null}`
- `{t:'ems', kind:'run', run:AgentRun}`
- `{t:'ems', kind:'specialist', task_name, status, summary?}`
- `{t:'ems', kind:'reasoning_summary', messageId, summary, duration_s}  // never raw thinking; omp ThinkingContent is not emitted`

**t_snapshot**

- `{t:'snapshot', conversation, entries:AgentEntry[], working, activeTools} sent on first connect or when the Last-Event-ID is older than the Redis retention`

Mapping from current `AgentEvent` (frontend/types/agent.ts:83-87 {sequence,event_type,payload}):

| Current | New | Mismatch |
|---|---|---|
| sequence (per run_id) | seq (per conversation) | Different scope. Runs and turns interleave in one drawer. |
| message_delta {text} | message_update {message} | Delta vs full message, and no message id. |
| tool_exec {tool,success,arguments,result} | tool_execution_start/end | Only a terminal event exists, no call id or partial. success→!isError. |
| tool_error {call_id,message} | tool_execution_end isError:true | Separate event today. |
| experiment_created {experiment_id,task_id} | tool_execution_end(run_experiment).result.details | Not a tool event today. |
| specialist_running/completed/... | ems.specialist | Same data, new namespace. |
| completed {status} | agent_end + ems.run | Name, and run status is split out. |

Server emits only the new schema (clean cutover). Make AgentEvent.payload store the frame. Delete the `AgentEvent` TS type and parseToolExecEvent's `event_type` keying (tool-exec-card.tsx:66-67) once the store lands.

## Revised build order

| Step | Output | Depends | Days |
|---|---|---|---|
| B0 | ADR docs/adr/NNN-agent-streaming-transport.md (Celery+Redis Streams+fetch-SSE, frame v1, abort/cancel semantics). Update the port doc with the corrections above. | - | 0.5 |
| B1 | Wire the lead run to orchestrator.execute_lead_run, delete the duplicate loop in agent_task.py:78-121, use the configured provider. pytest. | B0 | 1 |
| B2 | Streaming adapter contract `iter_events`, OpenAI SSE parser, Fake streaming, gateway retry-before-first-delta. pytest with recorded chunk fixtures. | B0 | 2.5 |
| B3 | Migration (autogenerate): agent_turns, agent_events.run_id nullable + turn_id + UNIQUE(conversation_id,seq), AgentRun.celery_task_id, ExperimentStatus.CANCELLED. Frame Pydantic v2 models (schemas/agent_frames.py), Redis stream publisher, run_chat_turn task, LLM-driven send_message returning 202, SSE endpoint with ownership check, Last-Event-ID resume, heartbeat, rate limits. pytest: resume from N, replay after Redis eviction, foreign-user 404. | B1,B2 | 4 |
| B4 | Abort turn and cancel run endpoints, assert_turn_transition, cooperative checks in worker + experiment_runner checkpoints, revoke for queued. pytest per transition, idempotency, race with completion. | B3 | 2.5 |
| F1 | store.ts + AgentFrame TS types generated from or mirrored to B3 schemas + fixtureSource. Vitest per frame type, rAF coalescing via applyFrame flush. | B0 (schema) | 2 |
| F2 | Drawer on useSyncExternalStore, provider setters deleted, stories ported (also adds 720 px expand toggle; the doc's build order leaves out decision g4). | F1 | 2 |
| F3 | agent-markdown.tsx (marked, escape HTML, safeHref, CodeBlock) + streaming variant. Hostile story plus a Vitest XSS corpus (script, img onerror, javascript:/data: links, entity-encoded schemes). | - | 1.5 |
| F4 | Transcript: pairing, tail lock (reuse execution-log.tsx:106-113 follow pattern or omp :36-44), 100-row window, stream ghost, stop chip. | F1,F3 | 2 |
| F5 | Tool-render registry + ToolView + generic + run_experiment/plan_propose/collect_inputs/plan_diff. | F1 | 2 |
| F6 | Composer: IME guard, Stop→abort, queued chip, Textarea. | F2 | 1 |
| F7 | restSseSource over `apiStream()` in lib/api (fetch-SSE, backoff, Last-Event-ID). Delete use-agent-stream.ts and getStreamTicket. Wire RunProgressCard onCancel (agent-drawer.tsx:359) and Stop. | B3,B4,F2 | 2 |
| F8 | EMS renderers forecast_run/dataset_inspect/explanation. | F5 | 2 |
| F9 | Playwright e2e on local stack with Fake streaming adapter: send→tokens grow→message_end; reload mid-stream resumes without duplicates; Stop yields 'aborted'; approve→cancel run shows cancelled. Plus storybook test-runner in CI. | F7 | 1.5 |
| F10 | Specialists → AgentsPanel shape. THIRD_PARTY_NOTICES + attribution headers (do per step, verify here). | F2 | 1 |

- Total ≈ 13 backend+ADR days plus 17.5 frontend+e2e days, i.e. 30.5 dev-days of effort. With two parallel tracks (backend B*, frontend F1-F6 against fixtureSource) it is about 17 calendar days; one dev is about 27.5 working days after overlap [INFERENCE].
- F1-F6 depend only on the frame schema, so freeze it in B0 to unblock the frontend early.
- Security items missing from the doc: per-conversation ownership on stream/abort/cancel (reuse get_conversation(user_id, workspace_id), conversation_service.py:138); JWT not in URL; rate limits on send/abort/cancel; markdown XSS corpus test; a cap on concurrent SSE streams per user (Redis counter); never emit raw reasoning_content (openai_responses.py:103 comment); never log prompt text.
- Every new page-level route still needs loading.tsx (none are planned; the drawer is a component).

## Top risks

1. Scope: there is no real LLM chat turn, and lead runs use FakeAdapter (conversation_service.py:190-215, agent_task.py:56). 'Token streaming' therefore means building agent behaviour, not just transport. Prompt, tool loop and InputCollector integration quality decide whether the result looks professional. Mitigation: B1/B2 first; Fake streaming adapter keeps UI work unblocked.
2. Run cancel is only cooperative. In-flight solver steps can't be stopped (experiment_runner.py:1392-1440 boundaries), so users may see 'cancelled' run long after the click. Mitigation: Show a 'cancelling' state; RUNNING→CANCELLED happens only when the worker confirms; document it in the ADR.
3. Event ordering and duplication: max+1 seq allocation (agent_repository.py:324-334), retries after partial output (gateway.py:40), and Redis eviction versus durable replay can cause gaps or duplicates in the store. Mitigation: Redis INCR seq, retry before the first delta only, client drops seq ≤ last, snapshot frame on gap.
4. SSE auth and proxies: the existing `?token=` JWT-in-URL pattern (deps.py:33) leaks to logs, and proxy buffering kills token streaming. Mitigation: fetch-SSE with Authorization header, X-Accel-Buffering:no (experiments.py:991), 15 s heartbeat, e2e behind the real proxy.
5. XSS via markdown of model output rendered with dangerouslySetInnerHTML (omp Markdown.tsx:91). Mitigation: Escape-all-HTML renderer + safeHref + hostile corpus test; optional DOMPurify as defence-in-depth [INFERENCE: not in deps].
6. Dead or duplicate code drifting: orchestrator.execute_lead_run vs agent_task loop, and the non-functional use-agent-stream hook. A new feature built on the wrong one wastes days. Mitigation: B1 cutover; delete the hook in F7.
