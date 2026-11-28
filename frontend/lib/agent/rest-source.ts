/**
 * REST AgentSource: request/response only via `lib/api/agent.ts` (plan §b F2).
 * Synthesises omp-shaped frames from finished HTTP payloads. Streaming and
 * abort land with ezc-wire (F11).
 */

import {
  approvePlan as approvePlanApi,
  cancelRun as cancelRunApi,
  createConversation,
  getConversation,
  getConversationHistory,
  sendMessage,
} from '@/lib/api/agent'
import type { AgentConversation, AgentMessage, AgentPlan, AgentRun, InputCard } from '@/types/agent'
import type { AgentEntry, AgentFrame, WireAgentEvent, WireMessage } from './frames'
import type { AgentSource } from './source'
import { formatAnswersOnly, type QuestionAnswer } from './questions'

export interface RestSourceOptions {
  getToken: () => string | null
  /**
   * Active conversation id shared with the provider. `connect(null)` only
   * binds `emit` and leaves this value alone so a pre-seeded store keeps its
   * id; `connect(id)` sets it and loads history; callers clear it on reset.
   */
  getConversationId: () => number | null
  setConversationId: (id: number | null) => void
}

type Emit = (frame: AgentFrame) => void

const NOT_SUPPORTED = (action: string) => new Error(`${action} is not supported on the REST agent source`)

function ts(iso: string | undefined): number {
  if (!iso) return Date.now()
  const n = Date.parse(iso)
  return Number.isFinite(n) ? n : Date.now()
}

/** Maps a persisted EMS message to an omp wire message (`msg_<db id>`). */
export function agentMessageToWire(message: AgentMessage): WireMessage {
  const id = `msg_${message.id}`
  const timestamp = ts(message.created_at)
  if (message.role === 'user') {
    return { role: 'user', id, content: message.content, timestamp }
  }
  if (message.message_type === 'error') {
    return {
      role: 'assistant',
      id,
      content: [{ type: 'text', text: message.content }],
      stopReason: 'error',
      errorMessage: message.content,
      timestamp,
    }
  }
  return {
    role: 'assistant',
    id,
    content: [{ type: 'text', text: message.content }],
    stopReason: 'stop',
    timestamp,
  }
}

function messageEntry(message: WireMessage): AgentEntry {
  return { type: 'message', id: message.id ?? `local_${message.timestamp}`, message }
}

function emitEvent(emit: Emit, event: WireAgentEvent): void {
  emit({ t: 'event', event })
}

export function formatInputValue(value: unknown): string {
  if (Array.isArray(value)) return value.join(', ')
  if (value == null) return ''
  return String(value)
}

/** Run polling cadence (plan §f F7): 2 s for the first minute, then 10 s. */
const RUN_POLL_FAST_MS = 2_000
const RUN_POLL_SLOW_MS = 10_000
const RUN_POLL_BACKOFF_AFTER_MS = 60_000

function isRunActive(run: AgentRun | null | undefined): run is AgentRun {
  return run != null && (run.status === 'queued' || run.status === 'running')
}

/**
 * REST transport for the agent drawer. While the conversation has a queued or
 * running run it polls the history endpoint (F7); idle conversations never poll.
 * Errors surface as a `notice` (level error) plus an assistant error turn.
 */
export function restSource(options: RestSourceOptions): AgentSource {
  let emit: Emit | null = null
  /** Mirrors entries landed through this source so snapshot emits can preserve them. */
  let entries: AgentEntry[] = []
  let conversation: AgentConversation | null = null
  /** Local ids must stay unique even for sends in the same millisecond (queued drains). */
  let localSeq = 0
  const localId = (prefix: string) => `${prefix}_${Date.now()}_${++localSeq}`

  const pushEntry = (message: WireMessage) => {
    const entry = messageEntry(message)
    entries = [...entries, entry]
    return entry
  }

  const requireEmit = (): Emit => {
    if (!emit) throw new Error('AgentSource.prompt called before connect')
    return emit
  }

  const requireToken = (): string => {
    const token = options.getToken()
    if (!token) throw new Error('Not authenticated')
    return token
  }

  const snapshot = (next: {
    conversation: AgentConversation | null
    entries: AgentEntry[]
    working: boolean
  }) => {
    entries = next.entries
    conversation = next.conversation
    requireEmit()({
      t: 'snapshot',
      conversation: next.conversation,
      entries: next.entries,
      working: next.working,
      activeTools: [],
    })
  }

  const emitReasoning = (out: Emit, message: AgentMessage) => {
    if (!message.reasoning_summary && message.reasoning_duration_s == null) return
    out({
      t: 'ems',
      kind: 'reasoning_summary',
      messageId: `msg_${message.id}`,
      summary: message.reasoning_summary ?? '',
      duration_s: message.reasoning_duration_s ?? 0,
    })
  }

  const emitHistoryEms = (out: Emit, cards: InputCard[], plan: AgentPlan | null, run: AgentRun | null) => {
    out({ t: 'ems', kind: 'cards', cards })
    out({ t: 'ems', kind: 'plan', plan })
    out({ t: 'ems', kind: 'questions', questions: null })
    out({ t: 'ems', kind: 'run', run })
  }

  const emitConversation = (out: Emit, next: AgentConversation) => {
    if (conversation && conversation.id !== next.id) return
    conversation = next
    out({ t: 'ems', kind: 'conversation', conversation: next })
  }

  const loadHistory = async (id: number, cancelled: () => boolean) => {
    const out = requireEmit()
    const token = requireToken()
    emitEvent(out, { type: 'agent_start' })
    try {
      const [conv, history] = await Promise.all([getConversation(id, token), getConversationHistory(id, token)])
      if (cancelled()) return
      const nextEntries = history.messages.map(message => messageEntry(agentMessageToWire(message)))
      snapshot({ conversation: conv, entries: nextEntries, working: false })
      for (const message of history.messages) emitReasoning(out, message)
      emitHistoryEms(out, history.cards, history.plan, history.run)
      syncPolling(id, history.run)
    } catch {
      if (cancelled()) return
      emitEvent(out, { type: 'notice', level: 'error', message: 'Could not load this conversation. Try again.' })
      const errorMessage: WireMessage = {
        role: 'assistant',
        id: localId('local_err'),
        content: [{ type: 'text', text: 'Could not load this conversation. Try again.' }],
        stopReason: 'error',
        errorMessage: 'Could not load this conversation. Try again.',
        timestamp: Date.now(),
      }
      snapshot({
        conversation: conversation?.id === id ? conversation : null,
        entries: [messageEntry(errorMessage)],
        working: false,
      })
    } finally {
      if (!cancelled()) emitEvent(out, { type: 'agent_end' })
    }
  }

  // ── Run polling (F7) ────────────────────────────────────────────────────────
  let pollTimer: number | undefined
  let pollInFlight = false
  let pollConversationId: number | null = null
  let pollStartedAt = 0
  /** Bumped on every stop so in-flight responses from an old poll are dropped. */
  let pollGeneration = 0
  let visibilityBound = false

  const onVisibility = () => {
    if (pollConversationId == null || document.hidden || pollTimer !== undefined || pollInFlight) return
    void pollOnce(pollGeneration)
  }

  const stopPolling = () => {
    pollGeneration++
    pollConversationId = null
    clearTimeout(pollTimer)
    pollTimer = undefined
    if (visibilityBound) {
      document.removeEventListener('visibilitychange', onVisibility)
      visibilityBound = false
    }
  }

  const scheduleNext = (generation: number) => {
    if (generation !== pollGeneration || pollConversationId == null) return
    // Hidden tab: no timer; `visibilitychange` resumes with an immediate poll.
    if (typeof document !== 'undefined' && document.hidden) return
    const delay = Date.now() - pollStartedAt < RUN_POLL_BACKOFF_AFTER_MS ? RUN_POLL_FAST_MS : RUN_POLL_SLOW_MS
    pollTimer = window.setTimeout(() => {
      pollTimer = undefined
      void pollOnce(generation)
    }, delay)
  }

  const pollOnce = async (generation: number) => {
    const id = pollConversationId
    const out = emit
    const token = options.getToken()
    if (generation !== pollGeneration || id == null || !out || !token) return
    const current = options.getConversationId()
    if (current != null && current !== id) {
      stopPolling()
      return
    }
    pollInFlight = true
    try {
      const [conv, history] = await Promise.all([getConversation(id, token), getConversationHistory(id, token)]).finally(
        () => {
          pollInFlight = false
        },
      )
      if (generation !== pollGeneration || emit !== out) return
      const shown = new Set(entries.map(entry => entry.id))
      for (const message of history.messages) {
        if (message.role !== 'assistant') continue
        const wire = agentMessageToWire(message)
        if (wire.id && shown.has(wire.id)) continue
        pushEntry(wire)
        emitEvent(out, { type: 'message_end', message: wire })
        emitReasoning(out, message)
      }
      out({ t: 'ems', kind: 'run', run: history.run })
      emitConversation(out, conv)
      if (!isRunActive(history.run)) {
        stopPolling()
        return
      }
    } catch {
      if (generation !== pollGeneration) return
      // Transient failure: keep the cadence; the next tick retries.
    }
    scheduleNext(generation)
  }

  /** Starts polling for an active run of `conversationId`, or stops it for any other run state. */
  const syncPolling = (conversationId: number, run: AgentRun | null | undefined) => {
    if (!isRunActive(run)) {
      if (pollConversationId === conversationId) stopPolling()
      return
    }
    if (pollConversationId === conversationId) return
    stopPolling()
    pollConversationId = conversationId
    pollStartedAt = Date.now()
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVisibility)
      visibilityBound = true
    }
    scheduleNext(pollGeneration)
  }

  return {
    capabilities: { abort: false, stream: false },

    connect(conversationId, emitFn) {
      emit = emitFn
      let cancelled = false
      if (conversationId != null) {
        // Conversation switch: the old conversation's run poll stops here.
        stopPolling()
        options.setConversationId(conversationId)
        entries = []
        conversation = null
        void loadHistory(conversationId, () => cancelled)
      }
      // conversationId == null: bind emit only; keep getConversationId() as-is
      // so a pre-seeded store (stories) still prompts against the seeded id.
      return () => {
        cancelled = true
        if (emit === emitFn) {
          emit = null
          stopPolling()
        }
      }
    },

    async prompt(text: string) {
      const content = text.trim()
      if (!content) return
      const out = requireEmit()
      const token = requireToken()
      emitEvent(out, { type: 'agent_start' })

      const userWire: WireMessage = {
        role: 'user',
        id: localId('local'),
        content,
        timestamp: Date.now(),
      }

      try {
        let conversationId = options.getConversationId()
        if (conversationId == null) {
          const created = await createConversation(token)
          conversationId = created.id
          options.setConversationId(created.id)
          conversation = created
          pushEntry(userWire)
          snapshot({ conversation: created, entries, working: true })
        } else {
          pushEntry(userWire)
          emitEvent(out, { type: 'message_end', message: userWire })
        }

        // The endpoint returns the recent history, not just this turn's reply;
        // emit only assistant messages the drawer has not shown yet.
        const response = await sendMessage(conversationId, content, token)
        const shown = new Set(entries.map(entry => entry.id))
        for (const message of response.messages) {
          if (message.role !== 'assistant') continue
          const wire = agentMessageToWire(message)
          if (wire.id && shown.has(wire.id)) continue
          pushEntry(wire)
          emitEvent(out, { type: 'message_end', message: wire })
          emitReasoning(out, message)
        }
        if (response.cards) out({ t: 'ems', kind: 'cards', cards: response.cards })
        if (response.plan) out({ t: 'ems', kind: 'plan', plan: response.plan })
        out({
          t: 'ems',
          kind: 'questions',
          questions: response.questions?.length ? response.questions : null,
        })
      } catch {
        emitEvent(out, {
          type: 'notice',
          level: 'error',
          message: 'The agent could not answer. Check the connection and send again.',
        })
        const errorMessage: WireMessage = {
          role: 'assistant',
          id: localId('local_err'),
          content: [{ type: 'text', text: 'The agent could not answer. Check the connection and send again.' }],
          stopReason: 'error',
          errorMessage: 'The agent could not answer. Check the connection and send again.',
          timestamp: Date.now(),
        }
        pushEntry(errorMessage)
        emitEvent(out, { type: 'message_end', message: errorMessage })
      } finally {
        emitEvent(out, { type: 'agent_end' })
      }
    },

    async answer(pairs: readonly QuestionAnswer[]) {
      // The Python agent extracts inputs by keyword from the message text; echoing
      // the question lets it pick terms from the question instead of the answer
      // (live 2026-10-09: "forecasting or optimisation?" + "optimisation" was stored
      // as service=forecasting). So this source sends the answers only.
      const text = formatAnswersOnly(pairs)
      if (text) await this.prompt(text)
    },

    async updateInput(field: string, value: unknown) {
      await this.prompt(`Set ${field} to ${formatInputValue(value)}`)
    },

    async approvePlan(plan: Pick<AgentPlan, 'id' | 'version' | 'content_hash'>) {
      const out = requireEmit()
      const token = requireToken()
      const conversationId = options.getConversationId() ?? conversation?.id
      if (conversationId == null) throw new Error('No active conversation')
      emitEvent(out, { type: 'agent_start' })
      try {
        const approval = await approvePlanApi(conversationId, plan, token)
        out({ t: 'ems', kind: 'plan', plan: approval.plan })
        out({ t: 'ems', kind: 'run', run: approval.run })
        emitConversation(out, approval.conversation)
        syncPolling(conversationId, approval.run)
      } catch {
        emitEvent(out, {
          type: 'notice',
          level: 'error',
          message: 'Could not approve the plan. It may have changed; reload the conversation and try again.',
        })
        const errorMessage: WireMessage = {
          role: 'assistant',
          id: localId('local_err'),
          content: [
            {
              type: 'text',
              text: 'Could not approve the plan. It may have changed; reload the conversation and try again.',
            },
          ],
          stopReason: 'error',
          errorMessage: 'Could not approve the plan. It may have changed; reload the conversation and try again.',
          timestamp: Date.now(),
        }
        pushEntry(errorMessage)
        emitEvent(out, { type: 'message_end', message: errorMessage })
      } finally {
        emitEvent(out, { type: 'agent_end' })
      }
    },

    async abort() {
      throw NOT_SUPPORTED('abort')
    },

    async cancelRun(runId: number) {
      const out = requireEmit()
      const token = requireToken()
      const conversationId = options.getConversationId() ?? conversation?.id
      if (conversationId == null) throw new Error('No active conversation')
      try {
        const res = await cancelRunApi(conversationId, runId, token)
        out({ t: 'ems', kind: 'run', run: res.run })
        emitConversation(out, res.conversation)
        syncPolling(conversationId, res.run)
      } catch {
        emitEvent(out, { type: 'notice', level: 'error', message: 'Could not cancel the run. Try again.' })
      }
    },
  }
}
