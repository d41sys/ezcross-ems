// Adapted from oh-my-pi collab-web packages/collab-web/src/lib/client.ts (MIT, © Mario Zechner / Stencil Labs)
/**
 * Client-side agent conversation replica.
 *
 * Applies {@link AgentFrame}s in arrival order and exposes an immutable
 * {@link AgentSnapshot} through a `useSyncExternalStore`-compatible
 * `subscribe`/`getSnapshot` pair. The snapshot object (and every replaced
 * collection inside it) gets a new reference per commit, so React change
 * detection is reference equality all the way down.
 *
 * High-rate frames (`message_update`, `tool_execution_update`) are applied
 * immediately but published at most once per animation frame; every other
 * frame publishes synchronously, flushing pending state with it, so the
 * published end state is unchanged. Frames that change nothing publish nothing.
 */

import type { AgentConversation, AgentPlan, AgentRun, InputCard } from '@/types/agent'
import type {
  ActiveTool,
  AgentContextUsage,
  AgentEntry,
  AgentFrame,
  AgentModel,
  AssistantMessage,
  EmsFrame,
  NoticeLevel,
  SpecialistSnapshot,
  WireAgentEvent,
} from './frames'
import type { ModelSignInState } from './generated/ezc-wire.js'
import type { QuestionChoices } from './questions'
import {
  EMPTY_EDIT_HISTORY,
  extractAgentEditFromToolResult,
  recordAgentEdit as appendAgentEdit,
  redoAgentEdit,
  undoAgentEdit,
  type AgentEditHistory,
  type AgentEditInput,
  type AgentEditRecord,
} from './edit-history'

export type ConnectionPhase = 'idle' | 'connecting' | 'live' | 'reconnecting' | 'ended'

interface Notice {
  id: number
  level: NoticeLevel
  message: string
  at: number
}

export interface ReasoningSummary {
  summary: string
  durationS: number
}

export interface AgentSnapshot {
  phase: ConnectionPhase
  conversation: AgentConversation | null
  entries: readonly AgentEntry[]
  /** Streaming assistant ghost; replaced by its entry on `message_end`. */
  stream: AssistantMessage | null
  streamDone: boolean
  activeTools: ReadonlyMap<string, ActiveTool>
  /** agent_start..agent_end. */
  working: boolean
  queuedCount: number
  /** Capped at {@link MAX_NOTICES}, newest last. */
  notices: readonly Notice[]
  // EMS
  cards: readonly InputCard[]
  plan: AgentPlan | null
  run: AgentRun | null
  questions: readonly string[] | null
  /** `ask_user` options by question text; a question without an entry is free text only. */
  questionChoices: Readonly<Record<string, QuestionChoices>>
  /** Specialist agent snapshots (omp AgentsPanel model). */
  specialists: readonly SpecialistSnapshot[]
  /** Keyed by assistant message id. */
  reasoningSummaries: ReadonlyMap<string, ReasoningSummary>
  /** Applied and undone agent edits for this conversation (oldest first). */
  editHistory: AgentEditHistory
  /** Set while the model's account needs a sign-in; belongs to the connection, not to a conversation. */
  modelSignIn: ModelSignInState | null
  /** Belongs to the connection too; `null` before it is known. */
  model: AgentModel | null
  contextUsage: AgentContextUsage | null
}

export const MAX_NOTICES = 50

/** Schedules `callback` once; returns its cancel function. */
export type FrameScheduler = (callback: () => void) => () => void

/** Commit delay when `requestAnimationFrame` is unavailable (tests, non-DOM hosts). */
const FRAME_FALLBACK_MS = 16

/** Runs `callback` on the next animation frame; returns its cancel function. */
const scheduleFrame: FrameScheduler = callback => {
  if (typeof requestAnimationFrame === 'function') {
    const id = requestAnimationFrame(callback)
    return () => cancelAnimationFrame(id)
  }
  const timer = setTimeout(callback, FRAME_FALLBACK_MS)
  return () => clearTimeout(timer)
}

const EMPTY_TOOLS: ReadonlyMap<string, ActiveTool> = new Map()
const EMPTY_SPECIALISTS: readonly SpecialistSnapshot[] = Object.freeze([])
const EMPTY_REASONING: ReadonlyMap<string, ReasoningSummary> = new Map()
const EMPTY_CHOICES: Readonly<Record<string, QuestionChoices>> = Object.freeze({})

export const INITIAL_SNAPSHOT: AgentSnapshot = Object.freeze({
  phase: 'idle',
  conversation: null,
  entries: [],
  stream: null,
  streamDone: false,
  activeTools: EMPTY_TOOLS,
  working: false,
  queuedCount: 0,
  notices: [],
  cards: [],
  plan: null,
  run: null,
  questions: null,
  questionChoices: EMPTY_CHOICES,
  specialists: EMPTY_SPECIALISTS,
  reasoningSummaries: EMPTY_REASONING,
  editHistory: EMPTY_EDIT_HISTORY,
  modelSignIn: null,
  model: null,
  contextUsage: null,
})

export interface AgentStoreOptions {
  /** Defers coalesced commits; defaults to {@link scheduleFrame}. */
  schedule?: FrameScheduler
  /** Clock for notice/tool timestamps; injectable for tests. */
  now?: () => number
}

export class AgentStore {
  readonly #listeners = new Set<() => void>()
  readonly #schedule: FrameScheduler
  readonly #now: () => number
  /** Working copy; published as a frozen-by-convention snapshot on commit. */
  #next: AgentSnapshot = INITIAL_SNAPSHOT
  #snapshot: AgentSnapshot = INITIAL_SNAPSHOT
  #cancelFrameCommit: (() => void) | null = null
  #noticeSeq = 0
  #entrySeq = 0

  constructor(options: AgentStoreOptions = {}) {
    this.#schedule = options.schedule ?? scheduleFrame
    this.#now = options.now ?? Date.now
  }

  subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener)
    return () => {
      this.#listeners.delete(listener)
    }
  }

  /** Cached stable reference; replaced per commit (at most once per animation frame for streaming frames). */
  getSnapshot = (): AgentSnapshot => this.#snapshot

  /** Applies one frame; high-rate frames publish on the next scheduled frame. */
  apply(frame: AgentFrame): void {
    this.#reduce(frame)
    // High-rate frames publish on the next animation frame.
    if (frame.t === 'event' && (frame.event.type === 'message_update' || frame.event.type === 'tool_execution_update')) {
      if (this.#cancelFrameCommit === null && this.#next !== this.#snapshot) {
        this.#cancelFrameCommit = this.#schedule(() => {
          this.#cancelFrameCommit = null
          this.#commit()
        })
      }
      return
    }
    this.#commit()
  }

  /** Applies one frame and publishes synchronously (tests, stories). */
  applyFrameForTest(frame: AgentFrame): void {
    this.#reduce(frame)
    this.#commit()
  }

  setPhase(phase: ConnectionPhase): void {
    if (this.#next.phase === phase) return
    this.#next = { ...this.#next, phase }
    this.#commit()
  }

  setQueuedCount(queuedCount: number): void {
    if (this.#next.queuedCount === queuedCount) return
    this.#next = { ...this.#next, queuedCount }
    this.#commit()
  }

  /** Records a reversible agent edit (idempotent by id/toolCallId) and returns it. */
  recordAgentEdit(input: AgentEditInput): AgentEditRecord {
    const nextHistory = appendAgentEdit(this.#next.editHistory, input, this.#now)
    if (nextHistory !== this.#next.editHistory) {
      this.#next = { ...this.#next, editHistory: nextHistory }
      this.#commit()
    }
    return nextHistory.find(item => item.toolCallId === input.toolCallId || (input.id !== undefined && item.id === input.id))!
  }

  /** Marks an applied agent edit as undone. Returns true when state changed. */
  undoEdit(id: string): boolean {
    const nextHistory = undoAgentEdit(this.#next.editHistory, id, this.#now)
    if (nextHistory === this.#next.editHistory) return false
    this.#next = { ...this.#next, editHistory: nextHistory }
    this.#commit()
    return true
  }

  /** Re-applies an undone agent edit. Returns true when state changed. */
  redoEdit(id: string): boolean {
    const nextHistory = redoAgentEdit(this.#next.editHistory, id)
    if (nextHistory === this.#next.editHistory) return false
    this.#next = { ...this.#next, editHistory: nextHistory }
    this.#commit()
    return true
  }

  /** Drops all conversation state (phase kept), e.g. when switching threads. */
  reset(): void {
    const { phase, modelSignIn, model } = this.#next
    this.#next = { ...INITIAL_SNAPSHOT, phase, modelSignIn, model }
    this.#commit()
  }

  /** Cancels a pending frame commit; the store stays usable. */
  dispose(): void {
    this.#cancelFrameCommit?.()
    this.#cancelFrameCommit = null
  }

  #commit(): void {
    if (this.#cancelFrameCommit !== null) {
      this.#cancelFrameCommit()
      this.#cancelFrameCommit = null
    }
    if (this.#next === this.#snapshot) return
    this.#snapshot = this.#next
    for (const listener of this.#listeners) listener()
  }

  #reduce(frame: AgentFrame): void {
    switch (frame.t) {
      case 'event':
        this.#applyEvent(frame.event)
        break
      case 'ems':
        this.#applyEms(frame)
        break
      case 'snapshot': {
        let editHistory: AgentEditHistory = EMPTY_EDIT_HISTORY
        for (const entry of frame.entries) {
          if (entry.type !== 'message' || entry.message.role !== 'toolResult' || entry.message.isError) continue
          const extracted = extractAgentEditFromToolResult(
            entry.message.toolCallId,
            entry.message.toolName,
            entry.message.details,
            entry.message.timestamp || this.#now(),
          )
          if (extracted) editHistory = appendAgentEdit(editHistory, extracted, this.#now)
        }
        this.#next = {
          ...this.#next,
          conversation: frame.conversation,
          entries: [...frame.entries],
          stream: frame.stream ?? null,
          streamDone: false,
          working: frame.working,
          activeTools: new Map(frame.activeTools.map(tool => [tool.toolCallId, tool])),
          editHistory,
        }
        break
      }
      default:
        // Unknown frame kind from a newer server: ignore.
        break
    }
  }

  #applyEvent(event: WireAgentEvent): void {
    const s = this.#next
    switch (event.type) {
      case 'message_start':
      case 'message_update':
        if (event.message.role === 'assistant') this.#next = { ...s, stream: event.message, streamDone: false }
        break
      case 'message_end': {
        const id = event.message.id
        const entry: AgentEntry = { type: 'message', id: id ?? `local_${++this.#entrySeq}`, message: event.message }
        // Upsert by id: a re-delivered message (polling, retries) replaces its entry, never duplicates it.
        const at = id == null ? -1 : s.entries.findIndex(e => e.type === 'message' && e.id === id)
        const entries = at === -1 ? [...s.entries, entry] : s.entries.map((e, i) => (i === at ? entry : e))
        let editHistory = s.editHistory
        if (event.message.role === 'toolResult' && !event.message.isError) {
          const extracted = extractAgentEditFromToolResult(
            event.message.toolCallId,
            event.message.toolName,
            event.message.details,
            event.message.timestamp || this.#now(),
          )
          if (extracted) editHistory = appendAgentEdit(editHistory, extracted, this.#now)
        }
        this.#next = {
          ...s,
          entries,
          ...(editHistory !== s.editHistory ? { editHistory } : null),
          // The landed entry replaces the ghost.
          ...(event.message.role === 'assistant' ? { stream: null, streamDone: true } : null),
        }
        break
      }
      case 'tool_execution_start': {
        const tool: ActiveTool = {
          toolCallId: event.toolCallId,
          toolName: event.toolName,
          args: event.args,
          intent: event.intent,
          startedAt: this.#now(),
        }
        this.#next = { ...s, activeTools: new Map(s.activeTools).set(event.toolCallId, tool) }
        break
      }
      case 'tool_execution_update': {
        const existing = s.activeTools.get(event.toolCallId)
        const tool: ActiveTool = existing
          ? { ...existing, partialResult: event.partialResult }
          : {
              toolCallId: event.toolCallId,
              toolName: event.toolName,
              args: event.args,
              partialResult: event.partialResult,
              startedAt: this.#now(),
            }
        this.#next = { ...s, activeTools: new Map(s.activeTools).set(event.toolCallId, tool) }
        break
      }
      case 'tool_execution_end': {
        const hasActive = s.activeTools.has(event.toolCallId)
        const extracted = event.isError
          ? null
          : extractAgentEditFromToolResult(event.toolCallId, event.toolName, event.result, this.#now())
        const editHistory = extracted ? appendAgentEdit(s.editHistory, extracted, this.#now) : s.editHistory
        if (!hasActive && editHistory === s.editHistory) break
        const activeTools = hasActive ? new Map(s.activeTools) : s.activeTools
        if (hasActive) (activeTools as Map<string, ActiveTool>).delete(event.toolCallId)
        this.#next = {
          ...s,
          ...(hasActive ? { activeTools } : null),
          ...(editHistory !== s.editHistory ? { editHistory } : null),
        }
        break
      }
      case 'agent_start':
        if (!s.working) this.#next = { ...s, working: true }
        break
      case 'agent_end':
        if (s.working) this.#next = { ...s, working: false }
        break
      case 'notice':
        this.#pushNotice(event.level, event.message)
        break
      default:
        // turn_start/turn_end/unknown: ignore.
        break
    }
  }

  #applyEms(frame: EmsFrame): void {
    const s = this.#next
    switch (frame.kind) {
      case 'cards':
        this.#next = { ...s, cards: [...frame.cards] }
        break
      case 'plan':
        this.#next = { ...s, plan: frame.plan }
        break
      case 'questions':
        this.#next = {
          ...s,
          questions: frame.questions ? [...frame.questions] : null,
          questionChoices: frame.questions && frame.choices ? frame.choices : EMPTY_CHOICES,
        }
        break
      case 'model-sign-in':
        this.#next = { ...s, modelSignIn: frame.signIn }
        break
      case 'model':
        this.#next = { ...s, model: frame.model }
        break
      case 'context':
        this.#next = { ...s, contextUsage: frame.usage }
        break
      case 'run':
        this.#next = { ...s, run: frame.run }
        break
      case 'conversation':
        // Ignore an update for a conversation the user already left.
        if (s.conversation && s.conversation.id !== frame.conversation.id) break
        this.#next = { ...s, conversation: frame.conversation }
        break
      case 'specialist': {
        const id = frame.id ?? frame.task_name
        const existingIndex = s.specialists.findIndex(sp => sp.id === id || sp.taskName === frame.task_name)
        const prev = existingIndex >= 0 ? s.specialists[existingIndex] : undefined
        const entry: SpecialistSnapshot = {
          id,
          taskName: frame.task_name,
          status: frame.status,
          ...(frame.purpose !== undefined || prev?.purpose !== undefined ? { purpose: frame.purpose ?? prev?.purpose } : {}),
          ...(frame.summary !== undefined || prev?.summary !== undefined ? { summary: frame.summary ?? prev?.summary } : {}),
          ...(frame.error !== undefined || prev?.error !== undefined ? { error: frame.error ?? prev?.error } : {}),
          ...(frame.started_at !== undefined || prev?.startedAt !== undefined
            ? { startedAt: frame.started_at ?? prev?.startedAt }
            : {}),
          ...(frame.finished_at !== undefined || prev?.finishedAt !== undefined
            ? { finishedAt: frame.finished_at ?? prev?.finishedAt }
            : {}),
          ...(frame.usage !== undefined || prev?.usage !== undefined ? { usage: frame.usage ?? prev?.usage } : {}),
          ...(frame.attempt !== undefined || prev?.attempt !== undefined
            ? { attempt: frame.attempt ?? prev?.attempt }
            : {}),
        }
        const nextSpecialists =
          existingIndex >= 0
            ? s.specialists.map((sp, i) => (i === existingIndex ? entry : sp))
            : [...s.specialists, entry]
        this.#next = { ...s, specialists: Object.freeze(nextSpecialists) }
        break
      }
      case 'reasoning_summary': {
        const value: ReasoningSummary = { summary: frame.summary, durationS: frame.duration_s }
        this.#next = { ...s, reasoningSummaries: new Map(s.reasoningSummaries).set(frame.messageId, value) }
        break
      }
      default:
        break
    }
  }

  #pushNotice(level: NoticeLevel, message: string): void {
    const notice: Notice = { id: ++this.#noticeSeq, level, message, at: this.#now() }
    const notices = [...this.#next.notices, notice]
    this.#next = { ...this.#next, notices: notices.length > MAX_NOTICES ? notices.slice(-MAX_NOTICES) : notices }
  }
}
