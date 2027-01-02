// Adapted from oh-my-pi collab-web packages/collab-web/src/lib/client.ts (MIT, © Mario Zechner / Stencil Labs)
/**
 * ezc-wire AgentSource (plan F11): talks to `ezc-server` over WebSocket and
 * folds `HostFrame`s into the same {@link AgentFrame}s the REST source emits, so
 * the store and reducer stay untouched.
 *
 * Handshake (ADR 0007): `openAgentSocket()` POSTs `/api/v1/agent/ws-ticket`,
 * opens the socket and sends `hello{proto,ticket}`; the host answers, in one
 * tick, `welcome`, a `snapshot` of the whole transcript and one
 * `approval-request` per approval that is still open. Nothing is sent before
 * the snapshot has landed.
 *
 * Reload and reconnect: the host keeps one session per user (and its JSONL log
 * across restarts), so every (re)connect, including a page reload, receives
 * the transcript again. The snapshot replaces the store's entries wholesale,
 * restores the working flag, the running tools and the partial reply, and so
 * also repairs events lost while the socket was down. Message ids are the
 * host's `<sessionId>:<index>`: a replayed message upserts, never duplicates.
 * After an unexpected close the source retries with backoff (1 s doubling to
 * 15 s, at most {@link WIRE_MAX_RECONNECTS} tries), with a fresh ticket each time.
 *
 * "New conversation" sends `new_session`; the host answers every attached tab
 * with an empty snapshot, or refuses with `session_busy` while a run is active.
 * `connect(conversationId)` never loads history.
 */

import { WIRE_PROTO, type ClientFrame, type SessionState } from '@/lib/agent/generated/ezc-wire.js'
import { openAgentSocket, type OpenAgentSocketOptions } from '@/lib/api/agent'
import { ApiError } from '@/lib/api/core'
import type { AgentEntry, AgentFrame, AgentModel, AssistantContent, AssistantMessage, WireMessage } from './frames'
import {
  parseHostFrame,
  type HostAgentEvent,
  type HostFrame,
  type HostMessage,
} from './ezc-wire-types'
import { formatAnswers, type QuestionAnswer, type QuestionChoices } from './questions'
import { formatInputValue } from './rest-source'
import type { AgentSource } from './source'
import type { ConnectionPhase } from './store'
import type { AgentPlan } from '@/types/agent'

type Emit = (frame: AgentFrame) => void

/* ── Frame mapping (HostFrame → AgentFrame) ─────────────────────────── */

const APPROVAL_ARGS_MAX = 4000

/** One assistant error turn plus the matching notice and `agent_end`: how a failed turn reads in the drawer. */
function failureFrames(message: string, id: string): AgentFrame[] {
  const errorMessage: WireMessage = {
    role: 'assistant',
    id,
    content: [{ type: 'text', text: message }],
    stopReason: 'error',
    errorMessage: message,
    timestamp: Date.now(),
  }
  return [
    { t: 'event', event: { type: 'notice', level: 'error', message } },
    { t: 'event', event: { type: 'message_end', message: errorMessage } },
    { t: 'event', event: { type: 'agent_end' } },
  ]
}

function approvalQuestion(frame: Extract<HostFrame, { t: 'approval-request' }>): string {
  let args = ''
  try {
    args = JSON.stringify(frame.args) ?? ''
  } catch {
    args = ''
  }
  if (args === '{}' || args === 'null') args = ''
  if (args.length > APPROVAL_ARGS_MAX) args = `${args.slice(0, APPROVAL_ARGS_MAX)}…`
  const what = frame.intent ? `${frame.toolName} (${frame.intent})` : frame.toolName
  return `Allow ${what}?${args ? ` Arguments: ${args}.` : ''} Reply "approve" to run it or "deny" to block it.`
}

const SESSION_OUTCOME_NOTICE: Record<string, { level: 'warning' | 'error'; message: string }> = {
  budget_turns: { level: 'warning', message: 'The agent stopped: turn budget reached.' },
  budget_tokens: { level: 'warning', message: 'The agent stopped: token budget reached.' },
  loop: { level: 'warning', message: 'The agent stopped: it was repeating itself.' },
  error: { level: 'error', message: 'The agent run ended with an error.' },
}

interface HostFrameMapper {
  /** Frames for one host frame, in emit order. `[]` for frames the drawer has no use for. */
  map(frame: HostFrame): AgentFrame[]
  /** Host approval id for an approval question the drawer is showing. */
  approvalFor(question: string): string | undefined
  /** Host question id and choices for an `ask_user` question the drawer is showing. */
  questionFor(question: string): { id: string; choices: QuestionChoices } | undefined
  /** The user answered the approval for `id`: drops its question. The run stays busy until the host ends it. */
  settleApproval(id: string): AgentFrame[]
  /** Drops pending approvals and questions when the socket goes away; the host re-sends them after the next hello. */
  dropPending(): AgentFrame[]
}

let mapperSeq = 0

/**
 * Stateful HostFrame → AgentFrame mapper. State is only what the wire does not
 * carry: fallback message ids for a host that sends none (the store upserts by
 * id) and pending approvals and `ask_user` questions.
 */
function createHostFrameMapper(): HostFrameMapper {
  const prefix = `wire_${++mapperSeq}`
  let seq = 0
  const nextId = (role: string) => `${prefix}_${role}_${++seq}`
  const openId: { user?: string; assistant?: string } = {}
  /** Approval question text → host approval id, in request order. */
  const approvals = new Map<string, string>()
  /** `ask_user` question text → host question id and choices, in request order. */
  const asks = new Map<string, { id: string; choices: QuestionChoices }>()

  let signIn = 'null'
  let model = 'null'
  let context = 'null'

  /** The model, its account and how full the conversation is ride on every session status; only a change is news. */
  const modelFrames = (state: SessionState | undefined): AgentFrame[] => {
    const frames: AgentFrame[] = []
    const nextSignIn = state?.signIn ?? null
    if (signIn !== (signIn = JSON.stringify(nextSignIn))) frames.push({ t: 'ems', kind: 'model-sign-in', signIn: nextSignIn })
    const nextModel: AgentModel | null = state?.model
      ? {
          id: state.model.id,
          name: state.model.name,
          provider: state.model.provider,
          ...(state.thinkingLevel ? { level: state.thinkingLevel } : {}),
          options: state.models ?? [],
        }
      : null
    if (model !== (model = JSON.stringify(nextModel))) frames.push({ t: 'ems', kind: 'model', model: nextModel })
    const { tokens, contextWindow } = state?.contextUsage ?? {}
    const nextContext = tokens != null && contextWindow != null ? { tokens, contextWindow } : null
    if (context !== (context = JSON.stringify(nextContext))) frames.push({ t: 'ems', kind: 'context', usage: nextContext })
    return frames
  }

  const questionsFrame = (): AgentFrame => {
    const questions = [...approvals.keys(), ...asks.keys()]
    return {
      t: 'ems',
      kind: 'questions',
      questions: questions.length > 0 ? questions : null,
      ...(asks.size > 0 ? { choices: Object.fromEntries([...asks].map(([question, ask]) => [question, ask.choices])) } : {}),
    }
  }
  const pendingCount = () => approvals.size + asks.size
  const clearPending = () => {
    approvals.clear()
    asks.clear()
  }

  const convert = (kind: 'start' | 'update' | 'end', raw: HostMessage): WireMessage => {
    if (raw.role === 'toolResult') {
      return {
        role: 'toolResult',
        id: raw.id ?? `${prefix}_tr_${raw.toolCallId}`,
        toolCallId: raw.toolCallId,
        toolName: raw.toolName,
        content: raw.content,
        ...(raw.details !== undefined ? { details: raw.details } : {}),
        isError: raw.isError,
        timestamp: raw.timestamp,
      }
    }
    const role = raw.role
    const id = raw.id ?? (kind === 'start' ? nextId(role) : (openId[role] ?? nextId(role)))
    openId[role] = kind === 'end' ? undefined : id
    if (raw.role === 'user') {
      return {
        role: 'user',
        id,
        content: raw.content,
        ...(raw.synthetic ? { synthetic: true } : {}),
        timestamp: raw.timestamp,
      }
    }
    // Raw model thinking never reaches the drawer (frames.ts: only reasoning_summary).
    const content = raw.content.filter((block): block is AssistantContent => block.type !== 'thinking')
    const message: AssistantMessage = {
      role: 'assistant',
      id,
      content,
      ...(raw.model ? { model: raw.model } : {}),
      ...(raw.stopReason ? { stopReason: raw.stopReason } : {}),
      ...(raw.errorMessage ? { errorMessage: raw.errorMessage } : {}),
      timestamp: raw.timestamp,
    }
    return message
  }

  const toEntry = (message: WireMessage): AgentEntry => ({ type: 'message', id: message.id ?? nextId(message.role), message })

  /** Closes the gate for `toolCallId` (approval or question) and drops its question. */
  const settle = (toolCallId: string): AgentFrame[] => {
    let closed = false
    for (const [question, id] of approvals) {
      if (id !== toolCallId) continue
      approvals.delete(question)
      closed = true
    }
    for (const [question, ask] of asks) {
      if (ask.id !== toolCallId) continue
      asks.delete(question)
      closed = true
    }
    return closed ? [questionsFrame()] : []
  }

  const mapEvent = (event: HostAgentEvent): AgentFrame[] => {
    switch (event.type) {
      case 'turn_start':
      case 'turn_end':
        return []
      case 'agent_end': {
        // The host denies pending approvals and cancels open questions when a run ends; the cards go with it.
        const cleared = pendingCount() > 0
        clearPending()
        const end: AgentFrame = { t: 'event', event: { type: 'agent_end' } }
        return cleared ? [questionsFrame(), end] : [end]
      }
      case 'message_start':
      case 'message_update':
      case 'message_end': {
        const message = convert(event.type === 'message_start' ? 'start' : event.type === 'message_update' ? 'update' : 'end', event.message)
        return [{ t: 'event', event: { type: event.type, message } }]
      }
      case 'tool_execution_start':
      case 'tool_execution_end':
        // An approval is keyed by its tool call: once the tool starts or ends, the gate is closed.
        return [...settle(event.toolCallId), { t: 'event', event }]
      default:
        return [{ t: 'event', event }]
    }
  }

  return {
    map(frame) {
      switch (frame.t) {
        case 'snapshot': {
          // The transcript is replaced wholesale: whatever the tab held before (also after a reconnect) is stale.
          const hadPending = pendingCount() > 0
          clearPending()
          const out: AgentFrame[] = [
            {
              t: 'snapshot',
              conversation: null,
              entries: frame.messages.map(message => toEntry(convert('end', message))),
              working: frame.isStreaming,
              activeTools: frame.activeTools.map(tool => ({ ...tool, startedAt: Date.now() })),
              stream: frame.stream?.role === 'assistant' ? (convert('update', frame.stream) as AssistantMessage) : null,
            },
          ]
          // Open approvals follow as `approval-request` frames from the host.
          if (hadPending) out.push(questionsFrame())
          return out
        }
        case 'event':
          return mapEvent(frame.event)
        case 'approval-request': {
          // The host re-sends open approvals on every attach: same id, same card.
          for (const id of approvals.values()) if (id === frame.id) return []
          let question = approvalQuestion(frame)
          if (approvals.has(question)) question = `${question} [${frame.id}]`
          approvals.set(question, frame.id)
          // The run stays busy: it is parked on this answer, and the drawer renders the card regardless of phase.
          return [questionsFrame()]
        }
        case 'approval-end':
          // Answered in this or another tab, or the run ended: the card goes everywhere.
          return settle(frame.id)
        case 'question-request': {
          // Re-sent on every attach like approvals: same id, same card.
          for (const ask of asks.values()) if (ask.id === frame.id) return []
          let question = frame.question
          if (asks.has(question) || approvals.has(question)) question = `${question} [${frame.id}]`
          asks.set(question, {
            id: frame.id,
            choices: {
              options: frame.options,
              ...(frame.recommended !== undefined ? { recommended: frame.recommended } : {}),
              ...(frame.confirmIssues ? { confirmIssues: frame.confirmIssues } : {}),
            },
          })
          return [questionsFrame()]
        }
        case 'question-end':
          // Answered in this or another tab, cancelled by Stop, or the run ended: the card goes everywhere.
          return settle(frame.id)
        case 'outcome': {
          // Tool outcomes ride in the toolResult message's `details`; only the run-level outcome is news.
          if (frame.toolCallId) return []
          const notice = SESSION_OUTCOME_NOTICE[frame.outcome]
          return notice ? [{ t: 'event', event: { type: 'notice', ...notice } }] : []
        }
        case 'error':
          if (frame.code === 'prompt_failed') return failureFrames(frame.message, nextId('err'))
          return [{ t: 'event', event: { type: 'notice', level: 'error', message: frame.message } }]
        // The snapshot after `welcome` carries the transcript and the working flag. `state` can trail the event
        // stream, so neither is trusted for anything but the model's account.
        case 'welcome':
        case 'state':
          return modelFrames(frame.state)
        // `bye` is connection control, handled by the source.
        default:
          return []
      }
    },
    approvalFor: question => approvals.get(question),
    questionFor: question => asks.get(question),
    settleApproval: settle,
    dropPending() {
      if (pendingCount() === 0) return []
      clearPending()
      return [questionsFrame()]
    },
  }
}

/* ── Source ─────────────────────────────────────────────────────────── */

/** Subset of `WebSocket` the source uses; tests inject a fake. */
export type WireSocket = Pick<WebSocket, 'send' | 'close' | 'addEventListener' | 'removeEventListener' | 'readyState'>

export interface EzcWireSourceOptions {
  getToken: () => string | null
  /** Overrides `NEXT_PUBLIC_EZC_SERVER_URL`. */
  serverUrl?: string
  /** Client name carried on `hello`. */
  name?: string
  /** Socket opener; defaults to {@link openAgentSocket} (ticket flow). */
  openSocket?: (options: OpenAgentSocketOptions) => Promise<WireSocket>
  onPhase?: (phase: ConnectionPhase) => void
}

export interface EzcWireSource extends AgentSource {
  /** Injects text into the running turn (omp `Agent.steer`). */
  steer(text: string): Promise<void>
  /** Queues text for when the run would stop (omp `Agent.followUp`). */
  followUp(text: string): Promise<void>
  /** Allows a pending approval request by host id. */
  approve(id: string): Promise<void>
  /** Rejects a pending approval request by host id. */
  deny(id: string, reason?: string): Promise<void>
  /** Asks the host for a fresh conversation (`new_session`); true once its empty snapshot arrived, false when refused. */
  newConversation(): Promise<boolean>
}

/**
 * The agent provider uses this source unless `NEXT_PUBLIC_EZC_WIRE_SOURCE` is `0`
 * (or `false`), which keeps the REST source. The default argument is the literal
 * env access Next.js inlines into the client bundle.
 */
export function isEzcWireSourceEnabled(flag: string | undefined = process.env.NEXT_PUBLIC_EZC_WIRE_SOURCE): boolean {
  return flag !== '0' && flag !== 'false'
}

const WIRE_RECONNECT_BASE_MS = 1_000
const WIRE_RECONNECT_MAX_MS = 15_000
export const WIRE_MAX_RECONNECTS = 6
/** How long a send waits for the socket to become ready before the turn is reported as failed. */
export const WIRE_READY_TIMEOUT_MS = 10_000
/** Polls while the session has no token yet (the drawer connects before the session loads). */
const TOKEN_POLL_MS = 500
const TOKEN_POLL_MAX = 20
const OPEN = 1

const UNREACHABLE = 'The agent server is unreachable. Check the connection and send again.'
const PROTO_MISMATCH = 'The agent server speaks a different protocol version. Reload the page and try again.'
const SIGNED_OUT = 'Your session has expired. Sign in again to use the agent.'
const NEW_SESSION_TIMEOUT = 'The agent server did not start a new conversation. Try again.'

const NOT_SUPPORTED = (action: string) => new Error(`${action} is not supported on the ezc-wire agent source`)

const APPROVE_WORDS = /^\s*(y|yes|approve|approved|allow|ok|okay|run|go)\b/i
const DENY_WORDS = /^\s*(n|no|deny|denied|block|stop|cancel)\b/i

export function ezcWireSource(options: EzcWireSourceOptions): EzcWireSource {
  const openSocket = options.openSocket ?? (openAgentSocket as (o: OpenAgentSocketOptions) => Promise<WireSocket>)
  const mapper = createHostFrameMapper()

  let emit: Emit | null = null
  let socket: WireSocket | null = null
  /** Bumped on every teardown/open so callbacks of an abandoned socket are ignored. */
  let generation = 0
  let opening = false
  /** Set once the socket's `welcome` and `snapshot` have both arrived: only then may anything be sent. */
  let welcomed = false
  /** Resolver of the `newConversation()` call waiting for the host's answer. */
  let newSessionWaiter: ((started: boolean) => void) | null = null
  /** No automatic reconnect: halted by a terminal failure, or disconnected. */
  let halted = false
  /** The host speaks another wire protocol: no retry can fix it. */
  let protoMismatch = false
  let attempt = 0
  let tokenPolls = 0
  let timer: ReturnType<typeof setTimeout> | undefined
  let waiters: ((ready: boolean) => void)[] = []
  let localSeq = 0

  const out = (frames: AgentFrame[]) => {
    if (!emit) return
    for (const frame of frames) emit(frame)
  }
  const fail = (message: string) => out(failureFrames(message, `wire_local_err_${Date.now()}_${++localSeq}`))
  /** Shows the error turn and tells the caller the text was not sent, so it stays with the user. */
  const refuse = (message: string): never => {
    fail(message)
    throw new Error(message)
  }
  const notify = (message: string) => out([{ t: 'event', event: { type: 'notice', level: 'error', message } }])
  const setPhase = (phase: ConnectionPhase) => options.onPhase?.(phase)

  const settleWaiters = (ready: boolean) => {
    const pending = waiters
    waiters = []
    for (const resolve of pending) resolve(ready)
  }

  const settleNewSession = (started: boolean) => {
    const waiter = newSessionWaiter
    newSessionWaiter = null
    waiter?.(started)
  }

  /** Detaches the current socket: its late events are ignored. Returns the new generation. */
  const abandonSocket = (): number => {
    const current = socket
    socket = null
    welcomed = false
    settleNewSession(false)
    generation++
    try {
      current?.close()
    } catch {
      // already closed
    }
    return generation
  }

  const scheduleReconnect = (gen: number) => {
    if (halted || gen !== generation) return
    attempt++
    if (attempt > WIRE_MAX_RECONNECTS) {
      setPhase('ended')
      settleWaiters(false)
      fail(UNREACHABLE)
      return
    }
    setPhase('reconnecting')
    const delay = Math.min(WIRE_RECONNECT_BASE_MS * 2 ** (attempt - 1), WIRE_RECONNECT_MAX_MS)
    clearTimeout(timer)
    timer = setTimeout(() => {
      timer = undefined
      void open()
    }, delay)
  }

  /** Stops reconnecting and tells the user once. `permanent` survives later user actions (protocol mismatch). */
  const halt = (message: string, permanent: boolean) => {
    halted = true
    protoMismatch = permanent
    clearTimeout(timer)
    abandonSocket()
    setPhase('ended')
    settleWaiters(false)
    fail(message)
  }

  const handleHostFrame = (frame: HostFrame) => {
    if (frame.t === 'welcome') {
      if (frame.proto !== WIRE_PROTO) {
        halt(PROTO_MISMATCH, true)
        return
      }
      attempt = 0
      setPhase('live')
      out(mapper.map(frame))
      return
    }
    if (frame.t === 'snapshot') {
      out(mapper.map(frame))
      // The snapshot follows `welcome` in the same tick; sends wait for it so a prompt never races the replay.
      if (!welcomed) {
        welcomed = true
        settleWaiters(true)
      }
      settleNewSession(true)
      return
    }
    if (frame.t === 'error' && (frame.code === 'session_busy' || frame.code === 'new_session_failed')) {
      settleNewSession(false)
    }
    if ((frame.t === 'error' && frame.code === 'proto_mismatch') || (frame.t === 'bye' && frame.reason === 'proto_mismatch')) {
      halt(PROTO_MISMATCH, true)
      return
    }
    if (frame.t === 'bye') {
      // The host is ending this socket (bad ticket, shutdown): drop it and reconnect with a fresh ticket.
      out(mapper.dropPending())
      scheduleReconnect(abandonSocket())
      return
    }
    out(mapper.map(frame))
  }

  const onMessage = (gen: number, data: unknown) => {
    if (gen !== generation || typeof data !== 'string') return
    // One frame per message; tolerate NDJSON-style batches.
    for (const line of data.split('\n')) {
      if (!line.trim()) continue
      const frame = parseHostFrame(line)
      if (frame) handleHostFrame(frame)
    }
  }

  const open = async (): Promise<void> => {
    if (opening || halted || !emit) return
    const token = options.getToken()
    if (!token) {
      // Not signed in yet: wait a little for the session, without consuming reconnect attempts.
      if (++tokenPolls > TOKEN_POLL_MAX) {
        settleWaiters(false)
        return
      }
      clearTimeout(timer)
      timer = setTimeout(() => {
        timer = undefined
        void open()
      }, TOKEN_POLL_MS)
      return
    }
    tokenPolls = 0
    opening = true
    const gen = ++generation
    setPhase(attempt === 0 ? 'connecting' : 'reconnecting')
    let ws: WireSocket
    try {
      ws = await openSocket({
        token,
        ...(options.serverUrl ? { serverUrl: options.serverUrl } : {}),
        ...(options.name ? { name: options.name } : {}),
      })
    } catch (error) {
      if (gen !== generation) return
      opening = false
      if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
        halt(SIGNED_OUT, false)
        return
      }
      scheduleReconnect(gen)
      return
    }
    if (gen === generation) opening = false
    if (gen !== generation) {
      // Disconnected while the ticket and socket were being set up.
      try {
        ws.close()
      } catch {
        // already closed
      }
      return
    }
    socket = ws
    ws.addEventListener('message', event => onMessage(gen, (event as MessageEvent).data))
    ws.addEventListener('close', () => {
      if (gen !== generation) return
      socket = null
      welcomed = false
      settleNewSession(false)
      out(mapper.dropPending())
      scheduleReconnect(gen)
    })
  }

  /** Resolves true once a welcomed socket exists; starts a connection attempt when none is in flight. */
  const whenReady = (): Promise<boolean> => {
    if (welcomed && socket?.readyState === OPEN) return Promise.resolve(true)
    if (!emit || protoMismatch) return Promise.resolve(false)
    if (!socket && !opening) {
      // A user action beats the backoff timer and gets a fresh retry budget.
      halted = false
      attempt = 0
      clearTimeout(timer)
      void open()
    }
    return new Promise<boolean>(resolve => {
      const done = (ready: boolean) => {
        clearTimeout(limit)
        resolve(ready)
      }
      const limit = setTimeout(() => {
        waiters = waiters.filter(w => w !== done)
        resolve(false)
      }, WIRE_READY_TIMEOUT_MS)
      waiters.push(done)
    })
  }

  const send = (frame: ClientFrame): boolean => {
    if (!welcomed || socket?.readyState !== OPEN) return false
    try {
      socket.send(JSON.stringify(frame))
      return true
    } catch {
      return false
    }
  }

  const sendOrThrow = async (frame: ClientFrame): Promise<void> => {
    if (!(await whenReady()) || !send(frame)) throw new Error('The agent connection is not open')
  }

  const decide = (answer: string, id: string): Promise<void> =>
    APPROVE_WORDS.test(answer) ? source.approve(id) : source.deny(id, DENY_WORDS.test(answer) ? undefined : answer.trim())

  const source: EzcWireSource = {
    capabilities: { abort: true, stream: true },

    connect(_conversationId, emitFn) {
      emit = emitFn
      halted = false
      protoMismatch = false
      attempt = 0
      tokenPolls = 0
      void open()
      return () => {
        if (emit !== emitFn) return
        emit = null
        halted = true
        opening = false
        clearTimeout(timer)
        timer = undefined
        abandonSocket()
        settleWaiters(false)
        setPhase('idle')
      }
    },

    async prompt(text: string) {
      const content = text.trim()
      if (!content) return
      if (!(await whenReady())) refuse(protoMismatch ? PROTO_MISMATCH : UNREACHABLE)
      // The host's own agent_start follows; emitting it now keeps the drawer busy across the round trip.
      out([{ t: 'event', event: { type: 'agent_start' } }])
      if (!send({ t: 'prompt', text: content })) refuse(UNREACHABLE)
    },

    async steer(text: string) {
      await sendOrThrow({ t: 'steer', text })
    },

    async followUp(text: string) {
      await sendOrThrow({ t: 'followUp', text })
    },

    async approve(id: string) {
      await sendOrThrow({ t: 'approve', id })
      out(mapper.settleApproval(id))
    },

    async deny(id: string, reason?: string) {
      await sendOrThrow({ t: 'deny', id, ...(reason ? { reason } : {}) })
      out(mapper.settleApproval(id))
    },

    async abort() {
      if (!send({ t: 'abort' })) {
        out([{ t: 'event', event: { type: 'notice', level: 'error', message: 'Could not stop the agent: the connection is not open.' } }])
      }
    },

    async answer(pairs: readonly QuestionAnswer[]) {
      const decisions = pairs.flatMap(p => {
        const id = mapper.approvalFor(p.question)
        return id === undefined ? [] : [{ id, answer: p.answer }]
      })
      const replies = pairs.flatMap(p => {
        const ask = mapper.questionFor(p.question)
        return ask === undefined ? [] : [{ ...ask, answer: p.answer.trim() }]
      })
      const rest = pairs.filter(p => mapper.approvalFor(p.question) === undefined && mapper.questionFor(p.question) === undefined)
      for (const d of decisions) await decide(d.answer, d.id)
      // The card goes when the host ends the question (`question-end`), not before: a refused answer keeps it.
      for (const r of replies) {
        const selected = r.choices.options.find(option => option.label === r.answer)
        await sendOrThrow({ t: 'answer', id: r.id, ...(selected ? { selected: selected.label } : { custom: r.answer }) })
      }
      const text = formatAnswers(rest)
      if (text) await source.prompt(text)
    },

    async updateInput(field: string, value: unknown) {
      await source.prompt(`Set ${field} to ${formatInputValue(value)}`)
    },

    async approvePlan(_plan: Pick<AgentPlan, 'id' | 'version' | 'content_hash'>) {
      throw NOT_SUPPORTED('approvePlan')
    },

    async cancelRun(_runId: number) {
      throw NOT_SUPPORTED('cancelRun')
    },

    async signInToModel() {
      await sendOrThrow({ t: 'sign_in' })
    },

    async setModel(id, level) {
      await sendOrThrow({ t: 'set_model', id, ...(level ? { level } : {}) })
    },

    async newConversation() {
      if (newSessionWaiter) return false
      if (!(await whenReady())) {
        notify(protoMismatch ? PROTO_MISMATCH : UNREACHABLE)
        return false
      }
      return new Promise<boolean>(resolve => {
        const limit = setTimeout(() => {
          settleNewSession(false)
          notify(NEW_SESSION_TIMEOUT)
        }, WIRE_READY_TIMEOUT_MS)
        newSessionWaiter = started => {
          clearTimeout(limit)
          resolve(started)
        }
        if (!send({ t: 'new_session' })) settleNewSession(false)
      })
    },
  }
  return source
}
